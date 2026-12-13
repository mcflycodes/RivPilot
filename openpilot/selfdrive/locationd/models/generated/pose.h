#pragma once
#include "rednose/helpers/ekf.h"
extern "C" {
void pose_update_4(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea);
void pose_update_10(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea);
void pose_update_13(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea);
void pose_update_14(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea);
void pose_err_fun(double *nom_x, double *delta_x, double *out_7959938245931822890);
void pose_inv_err_fun(double *nom_x, double *true_x, double *out_203828919578589990);
void pose_H_mod_fun(double *state, double *out_1815665512339055359);
void pose_f_fun(double *state, double dt, double *out_3227627434332574510);
void pose_F_fun(double *state, double dt, double *out_9161047043330639021);
void pose_h_4(double *state, double *unused, double *out_2577979133789301457);
void pose_H_4(double *state, double *unused, double *out_7686716895312674915);
void pose_h_10(double *state, double *unused, double *out_3642728610730168886);
void pose_H_10(double *state, double *unused, double *out_1911395006929646066);
void pose_h_13(double *state, double *unused, double *out_4402953528620403782);
void pose_H_13(double *state, double *unused, double *out_7547753353064543900);
void pose_h_14(double *state, double *unused, double *out_6631945602374841660);
void pose_H_14(double *state, double *unused, double *out_7251600368667791316);
void pose_predict(double *in_x, double *in_P, double *in_Q, double dt);
}