#pragma once
#include "rednose/helpers/ekf.h"
extern "C" {
void pose_update_4(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea);
void pose_update_10(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea);
void pose_update_13(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea);
void pose_update_14(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea);
void pose_err_fun(double *nom_x, double *delta_x, double *out_6653224628849761286);
void pose_inv_err_fun(double *nom_x, double *true_x, double *out_8098305749633627628);
void pose_H_mod_fun(double *state, double *out_7496129452622912797);
void pose_f_fun(double *state, double dt, double *out_2298217623447014302);
void pose_F_fun(double *state, double dt, double *out_1650013420833398839);
void pose_h_4(double *state, double *unused, double *out_6377460372542435176);
void pose_H_4(double *state, double *unused, double *out_3645688591262337569);
void pose_h_10(double *state, double *unused, double *out_5395510237285978927);
void pose_H_10(double *state, double *unused, double *out_7347212878757296808);
void pose_h_13(double *state, double *unused, double *out_3024673064860977580);
void pose_H_13(double *state, double *unused, double *out_433414765930004768);
void pose_h_14(double *state, double *unused, double *out_341946387159583312);
void pose_H_14(double *state, double *unused, double *out_317552265077146960);
void pose_predict(double *in_x, double *in_P, double *in_Q, double dt);
}