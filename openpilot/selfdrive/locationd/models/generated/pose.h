#pragma once
#include "rednose/helpers/ekf.h"
extern "C" {
void pose_update_4(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea);
void pose_update_10(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea);
void pose_update_13(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea);
void pose_update_14(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea);
void pose_err_fun(double *nom_x, double *delta_x, double *out_5570424995159241213);
void pose_inv_err_fun(double *nom_x, double *true_x, double *out_4177606764192039687);
void pose_H_mod_fun(double *state, double *out_5994720664739020871);
void pose_f_fun(double *state, double dt, double *out_1369284966286519620);
void pose_F_fun(double *state, double dt, double *out_5054665295847829778);
void pose_h_4(double *state, double *unused, double *out_8341578666833004235);
void pose_H_4(double *state, double *unused, double *out_7299505023931450010);
void pose_h_10(double *state, double *unused, double *out_4586371493724652385);
void pose_H_10(double *state, double *unused, double *out_6485080888306576205);
void pose_h_13(double *state, double *unused, double *out_5448281043111622753);
void pose_H_13(double *state, double *unused, double *out_4087231198599117209);
void pose_h_14(double *state, double *unused, double *out_1295172670072544638);
void pose_H_14(double *state, double *unused, double *out_3336264167591965481);
void pose_predict(double *in_x, double *in_P, double *in_Q, double dt);
}