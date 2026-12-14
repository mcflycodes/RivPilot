#pragma once
#include "rednose/helpers/ekf.h"
extern "C" {
void pose_update_4(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea);
void pose_update_10(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea);
void pose_update_13(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea);
void pose_update_14(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea);
void pose_err_fun(double *nom_x, double *delta_x, double *out_2275487498210483135);
void pose_inv_err_fun(double *nom_x, double *true_x, double *out_7285797199277700653);
void pose_H_mod_fun(double *state, double *out_5228933293453436095);
void pose_f_fun(double *state, double dt, double *out_1034984534060143373);
void pose_F_fun(double *state, double dt, double *out_1390193916833782155);
void pose_h_4(double *state, double *unused, double *out_8366690976064787400);
void pose_H_4(double *state, double *unused, double *out_619148513298522626);
void pose_h_10(double *state, double *unused, double *out_2452905894084202643);
void pose_H_10(double *state, double *unused, double *out_2997247964076746988);
void pose_h_13(double *state, double *unused, double *out_8415674336697069916);
void pose_H_13(double *state, double *unused, double *out_2593125312033810175);
void pose_h_14(double *state, double *unused, double *out_1413352740200881333);
void pose_H_14(double *state, double *unused, double *out_3344092343040961903);
void pose_predict(double *in_x, double *in_P, double *in_Q, double dt);
}